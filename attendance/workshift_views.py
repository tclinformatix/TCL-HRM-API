from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from django.db import transaction
from django.utils import timezone
import uuid

from .models import WorkShift, Company, CompanyDepartment, CompanyLocation
from .serializers import WorkShiftSerializer
from audit.models import CRUDLog

class WorkShiftViewSet(viewsets.GenericViewSet):
    """
    Custom ViewSet for WorkShift model with specified actions and CRUD logging.
    Does not use default ModelViewSet actions.
    """
    queryset = WorkShift.objects.all()
    serializer_class = WorkShiftSerializer
    permission_classes = [AllowAny]
    
    def get_client_info(self, request):
        """Get client IP and user agent for logging."""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
            
        return {
            'ip_address': ip,
            'user_agent': request.META.get('HTTP_USER_AGENT', '')
        }
    
    def create_log(self, request, action, model_name, record_id=None, changes=None):
        """Create a CRUD log entry."""
        client_info = self.get_client_info(request)
        
        # Only log if user is authenticated
        user = request.user if request.user.is_authenticated else None
        
        try:
            CRUDLog.objects.create(
                id=uuid.uuid4(),
                user=user,
                action=action,
                model_name=model_name,
                record_id=str(record_id) if record_id else None,
                timestamp=timezone.now(),
                ip_address=client_info['ip_address'],
                user_agent=client_info['user_agent'],
                changes=changes
            )
        except Exception as e:
            # Don't fail if logging fails - just print to console
            print(f"Error creating CRUD log: {str(e)}")
    
    @action(detail=False, methods=['get'], url_path='get-workshifts')
    def list_workshifts(self, request):
        """List all work shifts with optional filtering."""
        try:
            # Get query parameters for filtering
            company_id = request.query_params.get('company')
            department_id = request.query_params.get('department')
            location_id = request.query_params.get('location')
            is_night_shift = request.query_params.get('is_night_shift')
            
            # Start with all workshifts
            queryset = self.get_queryset()
            
            # Apply filters if provided
            if company_id:
                queryset = queryset.filter(company__id=company_id)
            if department_id:
                queryset = queryset.filter(department__id=department_id)
            if location_id:
                queryset = queryset.filter(location__id=location_id)
            if is_night_shift is not None:
                is_night = is_night_shift.lower() in ['true', '1', 'yes', 'y']
                queryset = queryset.filter(is_night_shift=is_night)
            
            # Serialize data
            serializer = self.get_serializer(queryset, many=True)
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='WorkShift',
                changes={'query_params': request.query_params.dict()}
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['get'], url_path='detail')
    def get_workshift(self, request, pk=None):
        """Get a specific work shift by ID."""
        try:
            workshift = self.get_object()
            serializer = self.get_serializer(workshift)
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='WorkShift',
                record_id=workshift.id,
                changes={'id': workshift.id}
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['post'], url_path='create-workshift')
    def create_workshift(self, request):
        """Create a new work shift."""
        try:
            serializer = self.get_serializer(data=request.data)
            if not serializer.is_valid():
                return Response(
                    {"detail": "Validation error", "errors": serializer.errors},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Create the work shift in a transaction
            with transaction.atomic():
                workshift = serializer.save()
                
                # Log the create action
                self.create_log(
                    request=request,
                    action='CREATE',
                    model_name='WorkShift',
                    record_id=workshift.id,
                    changes={'created_data': serializer.data}
                )
                
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    
    @action(detail=True, methods=['patch'], url_path='update-workshift')
    def update_workshift(self, request, pk=None):
        """Partially update an existing work shift."""
        try:
            workshift = self.get_object()
            
            # Store original data for logging
            original_data = self.get_serializer(workshift).data
            
            serializer = self.get_serializer(workshift, data=request.data, partial=True)
            if not serializer.is_valid():
                return Response(
                    {"detail": "Validation error", "errors": serializer.errors},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Update the work shift in a transaction
            with transaction.atomic():
                workshift = serializer.save()
                
                # Log the update action
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='WorkShift',
                    record_id=workshift.id,
                    changes={
                        'before': original_data,
                        'after': serializer.data,
                        'changed_fields': list(request.data.keys()),
                        'partial': True
                    }
                )
                
            return Response(serializer.data)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['delete'], url_path='delete-workshift')
    def delete_workshift(self, request, pk=None):
        """Delete a work shift."""
        try:
            workshift = self.get_object()
            
            # Store data for logging
            original_data = self.get_serializer(workshift).data
            
            # Delete the work shift in a transaction
            with transaction.atomic():
                workshift.delete()
                
                # Log the delete action
                self.create_log(
                    request=request,
                    action='DELETE',
                    model_name='WorkShift',
                    record_id=original_data.get('id'),
                    changes={'deleted_data': original_data}
                )
                
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['patch'], url_path='update-time-settings')
    def update_time_settings(self, request, pk=None):
        """Update time-related settings (start_time, end_time, break_duration_minutes, flexible_hours, grace_period_minutes, is_night_shift)."""
        try:
            workshift = self.get_object()
            
            # Get data from request
            start_time = request.data.get('start_time')
            end_time = request.data.get('end_time')
            break_duration_minutes = request.data.get('break_duration_minutes')
            flexible_hours = request.data.get('flexible_hours')
            grace_period_minutes = request.data.get('grace_period_minutes')
            is_night_shift = request.data.get('is_night_shift')
            
            # Store original values for logging
            original_data = {
                'start_time': str(workshift.start_time) if workshift.start_time else None,
                'end_time': str(workshift.end_time) if workshift.end_time else None,
                'break_duration_minutes': workshift.break_duration_minutes,
                'flexible_hours': workshift.flexible_hours,
                'grace_period_minutes': workshift.grace_period_minutes if hasattr(workshift, 'grace_period_minutes') else None,
                'is_night_shift': workshift.is_night_shift if hasattr(workshift, 'is_night_shift') else None
            }
            
            # Prepare updated data
            updated_data = {}
            
            # Update only provided fields
            if start_time is not None:
                workshift.start_time = start_time
                updated_data['start_time'] = start_time
            
            if end_time is not None:
                workshift.end_time = end_time
                updated_data['end_time'] = end_time
            
            if break_duration_minutes is not None:
                try:
                    break_duration = int(break_duration_minutes)
                    workshift.break_duration_minutes = break_duration
                    updated_data['break_duration_minutes'] = break_duration
                except (ValueError, TypeError):
                    return Response(
                        {"detail": "Break duration minutes must be an integer."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if flexible_hours is not None:
                workshift.flexible_hours = flexible_hours
                updated_data['flexible_hours'] = flexible_hours
                
            if grace_period_minutes is not None:
                try:
                    grace_period = int(grace_period_minutes)
                    workshift.grace_period_minutes = grace_period
                    updated_data['grace_period_minutes'] = grace_period
                except (ValueError, TypeError):
                    return Response(
                        {"detail": "Grace period minutes must be an integer."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                    
            if is_night_shift is not None:
                workshift.is_night_shift = is_night_shift
                updated_data['is_night_shift'] = is_night_shift
            
            # If nothing to update
            if not updated_data:
                return Response(
                    {"detail": "No time settings provided to update."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validate that end_time is after start_time if both are provided
            if start_time is not None and end_time is not None and workshift.start_time >= workshift.end_time:
                return Response(
                    {"detail": "End time must be after start time."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Save in a transaction
            with transaction.atomic():
                workshift.save()
                
                # Log the update action
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='WorkShift',
                    record_id=workshift.id,
                    changes={
                        'field': 'time_settings',
                        'before': original_data,
                        'after': {
                            'start_time': str(workshift.start_time) if workshift.start_time else None,
                            'end_time': str(workshift.end_time) if workshift.end_time else None,
                            'break_duration_minutes': workshift.break_duration_minutes,
                            'flexible_hours': workshift.flexible_hours,
                            'grace_period_minutes': workshift.grace_period_minutes if hasattr(workshift, 'grace_period_minutes') else None,
                            'is_night_shift': workshift.is_night_shift if hasattr(workshift, 'is_night_shift') else None
                        },
                        'updated_fields': list(updated_data.keys())
                    }
                )
            
            # Return updated values
            response_data = {
                'start_time': str(workshift.start_time) if workshift.start_time else None,
                'end_time': str(workshift.end_time) if workshift.end_time else None,
                'break_duration_minutes': workshift.break_duration_minutes,
                'flexible_hours': workshift.flexible_hours
            }
            
            # Add optional fields if they exist
            if hasattr(workshift, 'grace_period_minutes'):
                response_data['grace_period_minutes'] = workshift.grace_period_minutes
                
            if hasattr(workshift, 'is_night_shift'):
                response_data['is_night_shift'] = workshift.is_night_shift
                
            return Response(response_data)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['patch'], url_path='grace-period')
    def update_grace_period(self, request, pk=None):
        """Update grace period minutes."""
        try:
            workshift = self.get_object()
            
            # Get minutes from request
            minutes = request.data.get('grace_period_minutes')
            
            if minutes is None:
                return Response(
                    {"detail": "Grace period minutes value is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validate minutes
            try:
                minutes = int(minutes)
                if minutes < 0 or minutes > 120:
                    return Response(
                        {"detail": "Grace period minutes must be between 0 and 120."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            except (ValueError, TypeError):
                return Response(
                    {"detail": "Grace period minutes must be an integer."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Store original for logging
            original_minutes = workshift.grace_period_minutes
            
            # Update and save in a transaction
            with transaction.atomic():
                workshift.grace_period_minutes = minutes
                workshift.save()
                
                # Log the update action
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='WorkShift',
                    record_id=workshift.id,
                    changes={
                        'field': 'grace_period_minutes',
                        'before': original_minutes,
                        'after': minutes
                    }
                )
            
            return Response({
                'grace_period_minutes': workshift.grace_period_minutes,
                'detail': f"Grace period updated to {minutes} minutes."
            })
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
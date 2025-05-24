from audit.models import CRUDLog
from rest_framework import viewsets, serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from django.db import transaction
from django.utils import timezone
import uuid
from .serializers import EmployeeWorkScheduleSerializer
from . models import EmployeeWorkSchedule,EmployeeBasicInformation
from attendance.models import WorkShift
from business_company.models import Company

class EmployeeWorkScheduleViewSet(viewsets.ModelViewSet):
    """
    Custom ViewSet for EmployeeWorkSchedule model with specified actions and CRUD logging.
    Does not use default ModelViewSet actions.
    """
    queryset = EmployeeWorkSchedule.objects.all()
    serializer_class = EmployeeWorkScheduleSerializer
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

    @action(detail=False, methods=['post'], url_path='(?P<employee_code>[^/.]+)/create')

    def create_employee_schedule(self, request, employee_code=None):
        """Create a new employee work schedule for a specific employee."""
        try:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_code)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": "Employee not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Add employee to request data
            data = request.data.copy()
            data['employee'] = employee_code  # Use the employee code
            
            serializer = self.get_serializer(data=data)
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
            # Check for overlapping schedules
            effective_from = serializer.validated_data.get('effective_from')
            effective_to = serializer.validated_data.get('effective_to')
            
            overlapping_schedules = EmployeeWorkSchedule.objects.filter(
                employee=employee_code,
                effective_from__lte=effective_to,
                effective_to__gte=effective_from
            )
            
            if overlapping_schedules.exists():
                return Response(
                    {"detail": "This schedule overlaps with an existing schedule for this employee."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                # Create the schedule
                schedule = serializer.save()
                
                # Log the create action
                self.create_log(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeWorkSchedule',
                    record_id=schedule.id,
                    changes={
                        'id': schedule.id,
                        'employee': schedule.employee.employee_id,
                        'workshift_id': schedule.workshift.id,
                        'effective_from': str(schedule.effective_from),
                        'effective_to': str(schedule.effective_to),
                        'is_current': schedule.is_current
                    }
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
                return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    
    @action(detail=False, methods=['patch'], url_path='(?P<employee_code>[^/.]+)/update')
    def update_employee_schedule(self, request, employee_code=None):
        """Update an existing employee work schedule using employee code."""
        try:
            # Find the current schedule for this employee
            from django.utils import timezone
            today = timezone.now().date()
            
            schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee_code,
                effective_from__lte=today,
                effective_to__gte=today,
                is_current=True
            ).first()
            
            if not schedule:
                return Response(
                    {"detail": "No current work schedule found for this employee."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Store original values for logging
            original_data = {
                'employee': schedule.employee.employee_id,
                'workshift_id': schedule.workshift.id,
                'effective_from': str(schedule.effective_from),
                'effective_to': str(schedule.effective_to),
                'is_current': schedule.is_current
            }
            
            serializer = self.get_serializer(schedule, data=request.data, partial=True)
            if not serializer.is_valid():
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Update the schedule
                updated_schedule = serializer.save()
                
                # Log the update action
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeWorkSchedule',
                    record_id=updated_schedule.id,
                    changes={
                        'before': original_data,
                        'after': {
                            'employee': updated_schedule.employee.employee_id,
                            'workshift_id': updated_schedule.workshift.id,
                            'effective_from': str(updated_schedule.effective_from),
                            'effective_to': str(updated_schedule.effective_to),
                            'is_current': updated_schedule.is_current
                        },
                        'updated_fields': list(request.data.keys())
                    }
                )
                
                return Response(serializer.data)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['delete'], url_path='(?P<employee_code>[^/.]+)/delete')
    def delete_employee_schedule(self, request, employee_code=None):
        """Delete an employee work schedule using employee code."""
        try:
            # Find the current schedule for this employee
            from django.utils import timezone
            today = timezone.now().date()
            
            schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee_code,
                effective_from__lte=today,
                effective_to__gte=today,
                is_current=True
            ).first()
            
            if not schedule:
                return Response(
                    {"detail": "No current work schedule found for this employee."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Store data for logging
            schedule_data = {
                'employee': schedule.employee.employee_id,  # Changed to employee code
                'workshift_id': schedule.workshift.id,
                'effective_from': str(schedule.effective_from),
                'effective_to': str(schedule.effective_to),
                'is_current': schedule.is_current
            }
            
            schedule_id = schedule.id
            
            with transaction.atomic():
                # Delete the schedule
                schedule.delete()
                
                # Log the delete action
                self.create_log(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeWorkSchedule',
                    record_id=schedule_id,
                    changes=schedule_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'], url_path='(?P<employee_code>[^/.]+)/current')
    def get_current_schedule(self, request, employee_code=None):
        """Get the current work schedule for a specific employee."""
        try:
            from django.utils import timezone
            today = timezone.now().date()
            
            # Find the current schedule using employee code
            schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee_code,  # Use the employee field for the code
                effective_from__lte=today,
                effective_to__gte=today,
                is_current=True
            ).first()
            
            if not schedule:
                return Response(
                    {"detail": "No current work schedule found for this employee."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            serializer = self.get_serializer(schedule)
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='EmployeeWorkSchedule',
                record_id=schedule.id,
                changes={'employee_code': employee_code, 'current_date': str(today)}
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'], url_path='all-employees-schedules')
    def get_all_employees_schedules(self, request):
        """Get all work schedules for all employees across all companies."""
        try:
            from django.utils import timezone
            
            # Get all schedules
            queryset = EmployeeWorkSchedule.objects.all()
            
            # Optional filters
            current_only = request.query_params.get('current_only', 'false').lower() == 'true'
            if current_only:
                today = timezone.now().date()
                queryset = queryset.filter(
                    effective_from__lte=today,
                    effective_to__gte=today,
                    is_current=True
                )
            
            # Filter by date range
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            if start_date and end_date:
                queryset = queryset.filter(
                    effective_from__lte=end_date,
                    effective_to__gte=start_date
                )
            
            # Filter by workshift
            workshift_id = request.query_params.get('workshift_id')
            if workshift_id:
                queryset = queryset.filter(workshift_id=workshift_id)
            
            # Filter by specific employee
            employee_code = request.query_params.get('employee_code')
            if employee_code:
                queryset = queryset.filter(employee=employee_code)
            
            # Filter by company (optional)
            company_id = request.query_params.get('company_id')
            if company_id:
                # Get employees of specific company
                company_employees = EmployeeBasicInformation.objects.filter(company_id=company_id)
                employee_codes = list(company_employees.values_list('employee_id', flat=True))
                queryset = queryset.filter(employee__in=employee_codes)
            
            # Order by employee and effective_from
            queryset = queryset.order_by('employee', '-effective_from')
            
            # Apply pagination if needed
            page = self.paginate_queryset(queryset)
            if page is not None:
                serializer = self.get_serializer(page, many=True)
                
                # Log the read action
                self.create_log(
                    request=request,
                    action='READ',
                    model_name='EmployeeWorkSchedule',
                    changes={
                        'total_schedules': queryset.count(),
                        'filters': {
                            'current_only': current_only,
                            'start_date': start_date,
                            'end_date': end_date,
                            'workshift_id': workshift_id,
                            'employee_code': employee_code,
                            'company_id': company_id
                        }
                    }
                )
                
                # Get paginated response and add summary
                paginated_response = self.get_paginated_response(serializer.data)
                paginated_response.data['summary'] = {
                    'total_schedules': queryset.count(),
                    'total_employees': queryset.values('employee').distinct().count(),
                    'filters_applied': {
                        'current_only': current_only,
                        'start_date': start_date,
                        'end_date': end_date,
                        'workshift_id': workshift_id,
                        'employee_code': employee_code,
                        'company_id': company_id
                    }
                }
                
                return paginated_response
            
            # If no pagination
            serializer = self.get_serializer(queryset, many=True)
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='EmployeeWorkSchedule',
                changes={
                    'total_schedules': queryset.count(),
                    'filters': {
                        'current_only': current_only,
                        'start_date': start_date,
                        'end_date': end_date,
                        'workshift_id': workshift_id,
                        'employee_code': employee_code,
                        'company_id': company_id
                    }
                }
            )
            
            return Response({
                'summary': {
                    'total_schedules': queryset.count(),
                    'total_employees': queryset.values('employee').distinct().count(),
                    'filters_applied': {
                        'current_only': current_only,
                        'start_date': start_date,
                        'end_date': end_date,
                        'workshift_id': workshift_id,
                        'employee_code': employee_code,
                        'company_id': company_id
                    }
                },
                'schedules': serializer.data
            })
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

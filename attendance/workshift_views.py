from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db import transaction
from django.utils import timezone
import uuid

from .models import WorkShift, Company, CompanyDepartment, CompanyLocation
from .serializers import WorkShiftSerializer
from audit.models import CRUDLog
from employee.models import EmployeeBasicInformation,EmployeeWorkSchedule
from employee.serializers import EmployeeBasicInformationSerializer,EmployeeWorkScheduleSerializer
import datetime
from system_manager.utils.private_user_data import PrivateUserData
from .signals import disable_company_attendance_schedule,disable_company_auto_lock_schedule
from manage_permissions.manage_permission_decorators import require_permission

class WorkShiftViewSet(viewsets.GenericViewSet):
    """
    Custom ViewSet for WorkShift model with specified actions and CRUD logging.
    Does not use default ModelViewSet actions.
    """
    queryset = WorkShift.objects.all()
    serializer_class = WorkShiftSerializer
    permission_classes = [IsAuthenticated]
    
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

    def get_queryset(self):
        """Return the queryset for attendance settings."""
        # Get user company and location
        request = self.request
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        print(companies)
        if companies and locations:
            return WorkShift.objects.filter(company__in=companies,location__in=locations)
        return WorkShift.objects.none()
    
    @require_permission(['workshifts','employee-list','add-employee'],['view'])
    @action(detail=False, methods=['get'], url_path='get-workshifts')
    def list_workshifts(self, request):
        """List all work shifts with optional filtering."""
        try:
            # Get query parameters for filtering
            company_id = request.query_params.get('company')
            department_id = request.query_params.get('department')
            location_id = request.query_params.get('location')
            is_night_shift = request.query_params.get('is_night_shift')
            
            # Start with workshifts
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
    
    @require_permission(['restricted'],['view'])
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
    
    @require_permission(['workshifts'],['create'])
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
    
    
    @require_permission(['workshifts'],['update'])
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
    
    @require_permission(['workshifts'],['delete'])
    @action(detail=True, methods=['delete'], url_path='delete-workshift')
    def delete_workshift(self, request, pk=None):
        """Delete a work shift."""
        try:
            workshift = self.get_object()
            
            # Store data for logging
            original_data = self.get_serializer(workshift).data
            
            # Delete the work shift in a transaction
            with transaction.atomic():
                companies = list(workshift.company.all()) 
                for company in companies:
                    disable_company_attendance_schedule(company.id,workshift.pk)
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
    
    @require_permission(['workshifts'],['update'])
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
            if start_time is not None and end_time is not None:
                if workshift.start_time == workshift.end_time:
                    logger.info(f"24-hour shift detected for workshift {workshift.id}")
                elif workshift.start_time > workshift.end_time and not workshift.is_night_shift:
                    return Response(
                        {"detail": "End time must be after start time for day shifts."},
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
    
    @require_permission(['restricted'],['view'])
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
        
    @require_permission(['workshifts'],['view'])
    @action(detail=False,methods=['GET'],url_name='fetch-employees-workschedule',url_path='fetch-employees-workschedule')
    def fetch_employees_workschedule(self,request):
        try:

            company_id = request.query_params.get('company_id')
            location_id = request.query_params.get('location_id')
            department_id = request.query_params.get('department_id')
            errors = []
            response = []

            if not company_id:
                return Response({'error':'Atleast Compant ID is required'},status=status.HTTP_400_BAD_REQUEST)
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response({'error':f'Company with this ID, {company_id} does not exists'},status=status.HTTP_404_NOT_FOUND)
            employees = EmployeeBasicInformation.objects.filter(employee_company=company)
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id,company=company)
                except CompanyLocation.DoesNotExist:
                    return Response(
                        {"detail": f"Location with ID {location_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
                employees = employees.filter(employee_working_location=location)
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id,company=company)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"detail": f"Department with ID {department_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                employees = employees.filter(employee_department=department)
            for emp in employees:
                try:
                    workschedule = EmployeeWorkSchedule.objects.get(employee=emp)
                except EmployeeWorkSchedule.DoesNotExist:
                    errors.append({'error':f'No workschedule found for employee_id: {emp.employee_id}'})
                    workschedule = None
                work_serailizer = EmployeeWorkScheduleSerializer(workschedule).data
                employee_serializer = EmployeeBasicInformationSerializer(emp).data
                response.append({
                    'employee':employee_serializer,
                    'work_schedule':work_serailizer
                })

            return Response({'data':response},status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['workshifts'],['update'])
    @action(detail=False,methods=['PUT'],url_name='bult-employee-workshift',url_path='bulk-employee-workshift')
    def bulk_employee_workshift(self,request):
        try:
            workshift_id = request.data.get('workshift_id')
            employee_list = request.data.getlist('employee_id_list')
            effective_from = request.data.get('effective_from')
            effective_to = request.data.get('effective_to')
            is_current = request.data.get('is_current',False)

            error_count = []
            employee_workschedule_response = []

            if is_current == "true":
                is_current = True
            else:
                is_current = False

            if not employee_list:
                return Response({'error':'Atleast one employee needs to be selected'},status=status.HTTP_400_BAD_REQUEST)
            
            if not workshift_id:
                return Response({'error':'Workshift ID is required'},status=status.HTTP_400_BAD_REQUEST)
            
            if not effective_from:
                return Response({'error':'Effective from date is required'},status=status.HTTP_400_BAD_REQUEST)
            
            if not effective_to:
                return Response({'error':'Effective To date is required'},status=status.HTTP_400_BAD_REQUEST)
            
            effective_from = datetime.datetime.strptime(effective_from, '%Y-%m-%d').date()
            effective_to = datetime.datetime.strptime(effective_to, '%Y-%m-%d').date()
            try:
                workshift = WorkShift.objects.get(id=workshift_id)
            except WorkShift.DoesNotExist:
                return Response({'error':f'workshift with this ID, {workshift_id}, does not exists'},status=status.HTTP_400_BAD_REQUEST)


            for x in employee_list:
                employee = EmployeeBasicInformation.objects.get(employee_id=x)
                try:
                    employee_workschedule,created = EmployeeWorkSchedule.objects.get_or_create(employee = employee)
                    employee_workschedule.workshift = workshift
                    employee_workschedule.effective_from = effective_from
                    employee_workschedule.effective_to = effective_to
                    employee_workschedule.is_current = is_current
                    employee_workschedule.save()
                    serializer = EmployeeWorkScheduleSerializer(employee_workschedule).data
                    employee_workschedule_response.append(serializer)
                except:
                    error ={
                        'employee_id':employee.employee_id,
                        'error':'Could not register workshift for this employee'
                    }
                    error_count.append(error)

            return Response({
                'employees_work_schedule_update':employee_workschedule_response,
                'errors':error_count
            })

        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
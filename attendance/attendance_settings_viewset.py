from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from django.db import transaction
from django.utils import timezone
import uuid
from .models import AttendanceSettings,WorkShift
from audit.models import CRUDLog
from .serializers import AttendanceSettingsSerializer
from rest_framework.permissions import IsAuthenticated
from decimal import Decimal
from business_company.models import Company
from system_manager.utils.private_user_data import PrivateUserData
from .celery_beat import disable_company_attendance_schedule
from manage_permissions.manage_permission_decorators import require_permission

class AttendanceSettingsViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing attendance settings.
    Provides CRUD operations for company, tracking_methods, and working_days.
    """
    queryset = AttendanceSettings.objects.all()
    serializer_class = AttendanceSettingsSerializer
    permission_classes=[IsAuthenticated]
    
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

    def get_queryset(self,request):
        """Return the queryset for attendance settings."""
        # Get user company and location
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        print(companies)
        if companies:
            # Filter by company and location
            return AttendanceSettings.objects.filter(company__in=companies)
        return AttendanceSettings.objects.none()

    @require_permission(['attendance-settings'],['view'])
    @action(detail=False, methods=['get'], url_path='get-attendance-settings')
    def get_attendance_settings(self, request):
        """List all work schedule settings."""
        try:
            # Get all work schedules
            queryset = self.get_queryset(request)
            
            serializer = self.get_serializer(queryset, many=True)
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceSettings',
                record_id=None,
                changes={'query_params': request.query_params.dict()}
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'], url_path='company/(?P<company_id>[^/.]+)/get-attendance-settings-id')
    def get_attendance_settings_by_company(self, request, company_id=None):
        """Retrieve attendance settings for a specific company."""
        try:
            # Verify company exists and get attendance settings
            company = Company.objects.get(id=company_id)
            attendance_settings = company.attendance_settings
            
            serializer = self.get_serializer(attendance_settings)
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceSettings',
                record_id=attendance_settings.id,
                changes={'company_id': company_id}
            )
            
            return Response({
                'company_id': company_id,
                'company_name': company.name if hasattr(company, 'name') else 'Unknown',
                'attendance_settings': serializer.data
            })
            
        except Company.DoesNotExist:
            return Response(
                {"error": f"Company with ID {company_id} not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
        except AttributeError:
            return Response(
                {"error": f"No attendance settings found for company {company_id}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response(
                {"error": str(e)}, 
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['attendance-settings'],['create'])
    @action(detail=False, methods=['post'], url_path='create-attendance-settings')
    def create_attendance_settings(self, request):
        """Create new attendance settings for a company."""
        try:
            # Print request data for debugging
            print("Request data:", request.data)
            
            # Use the AttendanceSettingsSerializer
            serializer = AttendanceSettingsSerializer(data=request.data)
            
            if not serializer.is_valid():
                print("Validation errors:", serializer.errors)
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
            # Check for existing settings for the company
            company_id = serializer.validated_data.get('company').id
            if AttendanceSettings.objects.filter(company_id=company_id).exists():
                return Response(
                    {"detail": "Attendance settings already exist for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Create the settings in a transaction
            with transaction.atomic():
                # Create the settings
                attendance_settings = serializer.save()
                print(f"Created attendance settings with ID: {attendance_settings.id}")
                print(f"Tracking methods: {attendance_settings.tracking_methods}")
                print(f"Working days: {attendance_settings.working_days}")
                
                # Convert sets to lists for JSON serialization
                created_data = serializer.data.copy()
                
                # Log the create action - FIX: Convert serializer.data to JSON-serializable format
                self.create_log(
                    request=request,
                    action='CREATE',
                    model_name='AttendanceSettings',
                    record_id=attendance_settings.id,
                    changes={
                        'company_id': attendance_settings.company.id,
                        'tracking_methods': list(attendance_settings.tracking_methods),
                        'working_days': list(attendance_settings.working_days),
                        'standard_work_hours': float(attendance_settings.standard_work_hours),
                        'overtime_enabled': attendance_settings.overtime_enabled,
                        'geolocation_required': attendance_settings.geolocation_required,
                        'strict_attendance': attendance_settings.strict_attendance,
                        'auto_lock_enabled':attendance_settings.auto_lock_enabled,
                        'lock_day_of_month':attendance_settings.lock_day_of_month
                    }
                )
            
            # Return the result using the serializer
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            print(f"Exception occurred: {str(e)}")
            import traceback
            traceback.print_exc()
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['attendance-settings'],['update'])
    @action(detail=False, methods=['patch'], url_path='update-by-company/(?P<company_id>[^/.]+)')
    def update_by_company(self, request, company_id=None):
        """Update settings by company ID."""
        try:
            try:
                instance = AttendanceSettings.objects.get(company_id=company_id)
            except AttendanceSettings.DoesNotExist:
                return Response(
                    {"detail": f"No attendance settings found for company ID {company_id}."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Store original data for logging
            original_data = self.get_serializer(instance).data
            
            serializer = self.get_serializer(instance, data=request.data, partial=True)
            
            # Provide detailed validation errors
            if not serializer.is_valid():
                return Response(
                    {"detail": "Validation error", "errors": serializer.errors},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                updated_settings = serializer.save()
                
                # Log the update action - Fix JSON serialization issue
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='AttendanceSettings',
                    record_id=instance.id,
                    changes={
                        'before': {
                            'company_id': instance.company.id,
                            'tracking_methods': list(original_data['tracking_methods']),
                            'working_days': list(original_data['working_days']),
                            'standard_work_hours': float(original_data['standard_work_hours']),
                            'overtime_enabled': original_data['overtime_enabled'],
                            'geolocation_required': original_data['geolocation_required'],
                            'strict_attendance': original_data['strict_attendance'],
                            'auto_lock_enabled':original_data['auto_lock_enabled'],
                            'lock_day_of_month':original_data['lock_day_of_month']
                        },
                        'after': {
                            'company_id': updated_settings.company.id,
                            'tracking_methods': list(updated_settings.tracking_methods),
                            'working_days': list(updated_settings.working_days),
                            'standard_work_hours': float(updated_settings.standard_work_hours),
                            'overtime_enabled': updated_settings.overtime_enabled,
                            'geolocation_required': updated_settings.geolocation_required,
                            'strict_attendance': updated_settings.strict_attendance,
                            'auto_lock_enabled':updated_settings.auto_lock_enabled,
                            'lock_day_of_month':updated_settings.lock_day_of_month,
                        },
                        'changed_fields': list(request.data.keys())
                    }
                )
                
            return Response(serializer.data)
        except Exception as e:
            import traceback
            error_details = traceback.format_exc()
            return Response(
                {"detail": str(e), "traceback": error_details},
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['attendance-settings'],['delete'])
    @action(detail=False, methods=['delete'], url_path='delete-by-company/(?P<company_id>[^/.]+)')
    def delete_by_company(self, request, company_id=None):
        """Delete attendance settings by company ID."""
        try:
            try:
                instance = AttendanceSettings.objects.get(company_id=company_id)
            except AttendanceSettings.DoesNotExist:
                return Response(
                    {"detail": f"No attendance settings found for company ID {company_id}."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Store data for logging
            instance_id = instance.id
            serializer = self.get_serializer(instance)
            original_data = serializer.data
            
            with transaction.atomic():
                # Delete the instance
                workshifts_of_this_attendace_settings = WorkShift.objects.filter(company=instance.company)
                for workshift in workshifts_of_this_attendace_settings:
                    disable_company_attendance_schedule(instance.company.id, workshift.pk)
                    workshift.delete()
                instance.delete()
                
                # Log the delete action - Fix JSON serialization issue
                self.create_log(
                    request=request,
                    action='DELETE',
                    model_name='AttendanceSettings',
                    record_id=instance_id,
                    changes={
                        'deleted_data': {
                            'id': instance_id,
                            'company_id': company_id,
                            'tracking_methods': list(original_data['tracking_methods']),
                            'working_days': list(original_data['working_days']),
                            'standard_work_hours': float(original_data['standard_work_hours']),
                            'overtime_enabled': original_data['overtime_enabled'],
                            'geolocation_required': original_data['geolocation_required']
                        }
                    }
                )
                    
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            import traceback
            error_details = traceback.format_exc()
            return Response(
                {"detail": str(e), "traceback": error_details},
                status=status.HTTP_400_BAD_REQUEST
            )

from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from django.db import transaction
from django.utils import timezone
import uuid
from .models import AttendanceSettings
from audit.models import CRUDLog
from .serializers import AttendanceSettingsSerializer
from rest_framework.permissions import AllowAny
from decimal import Decimal

class AttendanceSettingsViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing attendance settings.
    Provides CRUD operations for company, tracking_methods, and working_days.
    """
    queryset = AttendanceSettings.objects.all()
    serializer_class = AttendanceSettingsSerializer
    permission_classes=[AllowAny]
    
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
    
    def list(self, request, *args, **kwargs):
        """List all attendance settings."""
        response = super().list(request, *args, **kwargs)
        
        # Log the read action
        self.create_log(
            request=request,
            action='READ',
            model_name='AttendanceSettings',
            changes={'query_params': request.query_params.dict()}
        )
        
        return response
    
    def retrieve(self, request, *args, **kwargs):
        """Retrieve a specific attendance settings record."""
        instance = self.get_object()
        response = super().retrieve(request, *args, **kwargs)
        
        # Log the read action
        self.create_log(
            request=request,
            action='READ',
            model_name='AttendanceSettings',
            record_id=instance.id,
            changes={'id': instance.id}
        )
        
        return response
    
    def create(self, request, *args, **kwargs):
        """Create attendance settings."""
        try:
            serializer = self.get_serializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            
            # Check for existing settings for the company
            company_id = serializer.validated_data.get('company').id
            if AttendanceSettings.objects.filter(company_id=company_id).exists():
                return Response(
                    {"detail": "Attendance settings already exist for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Create the settings in a transaction
            with transaction.atomic():
                self.perform_create(serializer)
                
                # Log the create action
                self.create_log(
                    request=request,
                    action='CREATE',
                    model_name='AttendanceSettings',
                    record_id=serializer.instance.id,
                    changes={'created_data': serializer.data}
                )
                
            headers = self.get_success_headers(serializer.data)
            return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['patch'], url_path='update-settings')
    def update_settings(self, request):
        """Update settings by company ID."""
        try:
            company_id = request.data.get('company')
            if not company_id:
                return Response({"detail": "Company ID is required."}, status=status.HTTP_400_BAD_REQUEST)
            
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
                serializer.save()
                
                # Log the update action
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='AttendanceSettings',
                    record_id=instance.id,
                    changes={
                        'before': original_data,
                        'after': serializer.data,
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
    
    def destroy(self, request, *args, **kwargs):
        """Delete attendance settings."""
        try:
            instance = self.get_object()
            
            # Store data for logging
            original_data = self.get_serializer(instance).data
            
            with transaction.atomic():
                self.perform_destroy(instance)
                
                # Log the delete action
                self.create_log(
                    request=request,
                    action='DELETE',
                    model_name='AttendanceSettings',
                    record_id=original_data.get('id'),
                    changes={'deleted_data': original_data}
                )
                
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['post'], url_path='create-tracking-methods')
    def create_tracking_methods(self, request):
        """Create or update tracking methods for a company."""
        try:
            company_id = request.data.get('company')
            methods = request.data.get('tracking_methods', [])
            
            # Ensure methods is a list, not a string representation of a list
            if isinstance(methods, str):
                try:
                    import ast
                    methods = ast.literal_eval(methods)
                except (ValueError, SyntaxError):
                    methods = [methods]  # Treat as single value
            
            if not company_id:
                return Response({"detail": "Company ID is required."}, status=status.HTTP_400_BAD_REQUEST)
                    
            if not methods:
                return Response({"detail": "At least one tracking method must be selected."}, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate methods
            valid_methods = [choice[0] for choice in AttendanceSettings.TRACKING_METHOD_CHOICES]
            for method in methods:
                if method not in valid_methods:
                    return Response(
                        {"detail": f"Invalid tracking method: {method}. Valid options are {valid_methods}"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Rest of your method...
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    @action(detail=True, methods=['get'], url_path='tracking-methods')
    def get_tracking_methods(self, request, pk=None):
        """Get tracking methods for specific settings."""
        try:
            instance = self.get_object()
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceSettings',
                record_id=instance.id,
                changes={
                    'field': 'tracking_methods',
                    'tracking_methods': instance.tracking_methods
                }
            )
            
            return Response({'tracking_methods': instance.tracking_methods})
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put', 'patch'], url_path='tracking-methods')
    def update_tracking_methods(self, request, pk=None):
        """Update tracking methods for specific settings."""
        try:
            instance = self.get_object()
            methods = request.data.get('tracking_methods', [])
            
            if not methods:
                return Response({"detail": "At least one tracking method must be selected."}, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate methods
            valid_methods = [choice[0] for choice in AttendanceSettings.TRACKING_METHOD_CHOICES]
            for method in methods:
                if method not in valid_methods:
                    return Response(
                        {"detail": f"Invalid tracking method: {method}. Valid options are {valid_methods}"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Store original for logging
            original_methods = instance.tracking_methods
            
            # Update and save in a transaction
            with transaction.atomic():
                instance.tracking_methods = methods
                instance.save()
                
                # Log the update action
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='AttendanceSettings',
                    record_id=instance.id,
                    changes={
                        'field': 'tracking_methods',
                        'before': original_methods,
                        'after': methods
                    }
                )
            
            return Response({'tracking_methods': instance.tracking_methods})
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['post'], url_path='working-days')
    def create_working_days(self, request):
        """Create or update working days for a company."""
        try:
            company_id = request.data.get('company')
            days = request.data.get('working_days', [])
            
            if not company_id:
                return Response({"detail": "Company ID is required."}, status=status.HTTP_400_BAD_REQUEST)
                
            if not days:
                return Response({"detail": "At least one working day must be selected."}, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate days
            valid_days = [choice[0] for choice in AttendanceSettings.DAY_CHOICES]
            for day in days:
                if day not in valid_days:
                    return Response(
                        {"detail": f"Invalid working day: {day}. Valid options are {valid_days}"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Find or create settings in a transaction
            with transaction.atomic():
                settings, created = AttendanceSettings.objects.get_or_create(
                    company_id=company_id,
                    defaults={
                        'tracking_methods': ['biometric', 'mobile'],
                        'working_days': days,
                        'standard_work_hours': 8.0,
                        'grace_period_minutes': 15
                    }
                )
                
                if created:
                    # Log creation
                    self.create_log(
                        request=request,
                        action='CREATE',
                        model_name='AttendanceSettings',
                        record_id=settings.id,
                        changes={
                            'field': 'working_days',
                            'created': True,
                            'working_days': days
                        }
                    )
                else:
                    # Log the original value before update
                    original_days = settings.working_days
                    
                    # Update existing settings
                    settings.working_days = days
                    settings.save()
                    
                    # Log update
                    self.create_log(
                        request=request,
                        action='UPDATE',
                        model_name='AttendanceSettings',
                        record_id=settings.id,
                        changes={
                            'field': 'working_days',
                            'before': original_days,
                            'after': days
                        }
                    )
            
            return Response({
                'id': settings.id,
                'company': settings.company_id,
                'working_days': settings.working_days,
                'created': created
            })
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['get'], url_path='working-days')
    def get_working_days(self, request, pk=None):
        """Get working days for specific settings."""
        try:
            instance = self.get_object()
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceSettings',
                record_id=instance.id,
                changes={
                    'field': 'working_days',
                    'working_days': instance.working_days
                }
            )
            
            return Response({'working_days': instance.working_days})
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put', 'patch'], url_path='working-days')
    def update_working_days(self, request, pk=None):
        """Update working days for specific settings."""
        try:
            instance = self.get_object()
            days = request.data.get('working_days', [])
            
            if not days:
                return Response({"detail": "At least one working day must be selected."}, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate days
            valid_days = [choice[0] for choice in AttendanceSettings.DAY_CHOICES]
            for day in days:
                if day not in valid_days:
                    return Response(
                        {"detail": f"Invalid working day: {day}. Valid options are {valid_days}"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Store original for logging
            original_days = instance.working_days
            
            # Update and save in a transaction
            with transaction.atomic():
                instance.working_days = days
                instance.save()
                
                # Log the update action
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='AttendanceSettings',
                    record_id=instance.id,
                    changes={
                        'field': 'working_days',
                        'before': original_days,
                        'after': days
                    }
                )
            
            return Response({'working_days': instance.working_days})
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'], url_path='company/(?P<company_id>\d+)')
    def by_company(self, request, company_id=None):
        """Get attendance settings for a specific company."""
        try:
            settings = AttendanceSettings.objects.get(company_id=company_id)
            serializer = self.get_serializer(settings)
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceSettings',
                record_id=settings.id,
                changes={
                    'lookup_by': f'company:{company_id}'
                }
            )
            
            return Response(serializer.data)
        except AttendanceSettings.DoesNotExist:
            return Response(
                {"detail": "No attendance settings found for this company."},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @action(detail=False, methods=['post'], url_path='standard-work-hours')
    def create_standard_work_hours(self, request):
        """Create or standard work hours for a company."""
        try:
            company_id = request.data.get('company')
            hours = request.data.get('standard_work_hours')
            
            if not company_id:
                return Response({"detail": "Company ID is required."}, status=status.HTTP_400_BAD_REQUEST)
                
            if hours is None:
                return Response({"detail": "Standard work hours value is required."}, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate hours
            try:
                hours = float(hours)
                if hours < 1 or hours > 24:
                    return Response(
                        {"detail": "Standard work hours must be between 1 and 24."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            except (ValueError, TypeError):
                return Response(
                    {"detail": "Standard work hours must be a number."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Find or create settings in a transaction
            with transaction.atomic():
                settings, created = AttendanceSettings.objects.get_or_create(
                    company_id=company_id,
                    defaults={
                        'tracking_methods': ['biometric', 'mobile'],
                        'working_days': ['monday', 'tuesday', 'wednesday', 'thursday', 'friday'],
                        'standard_work_hours': hours,
                        'grace_period_minutes': 15,
                        'overtime_enabled': False,
                        'geolocation_required': False
                    }
                )
                
                if created:
                    # Log creation
                    self.create_log(
                        request=request,
                        action='CREATE',
                        model_name='AttendanceSettings',
                        record_id=settings.id,
                        changes={
                            'field': 'standard_work_hours',
                            'created': True,
                            'standard_work_hours': hours
                        }
                    )
                else:
                    # Log the original value before update
                    original_hours = float(settings.standard_work_hours)
                    
                    # Update existing settings
                    settings.standard_work_hours = Decimal(str(hours))
                    settings.save()
                    
                    # Log update
                    self.create_log(
                        request=request,
                        action='UPDATE',
                        model_name='AttendanceSettings',
                        record_id=settings.id,
                        changes={
                            'field': 'standard_work_hours',
                            'before': original_hours,
                            'after': hours
                        }
                    )
            
            return Response({
                'id': settings.id,
                'company': settings.company_id,
                'standard_work_hours': float(settings.standard_work_hours),
                'created': created
            })
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['get'], url_path='standard-work-hours')
    def get_standard_work_hours(self, request, pk=None):
        """Get standard work hours for specific settings."""
        try:
            instance = self.get_object()
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceSettings',
                record_id=instance.id,
                changes={
                    'field': 'standard_work_hours',
                    'standard_work_hours': float(instance.standard_work_hours)
                }
            )
            
            return Response({'standard_work_hours': float(instance.standard_work_hours)})
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put', 'patch'], url_path='standard-work-hours')
    def update_standard_work_hours(self, request, pk=None):
        """Update standard work hours for specific settings."""
        try:
            instance = self.get_object()
            hours = request.data.get('standard_work_hours')
            
            if hours is None:
                return Response({"detail": "Standard work hours value is required."}, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate hours
            try:
                hours = float(hours)
                if hours < 1 or hours > 24:
                    return Response(
                        {"detail": "Standard work hours must be between 1 and 24."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            except (ValueError, TypeError):
                return Response(
                    {"detail": "Standard work hours must be a number."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Store original for logging
            original_hours = float(instance.standard_work_hours)
            
            # Update and save in a transaction
            with transaction.atomic():
                instance.standard_work_hours = Decimal(str(hours))
                instance.save()
                
                # Log the update action
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='AttendanceSettings',
                    record_id=instance.id,
                    changes={
                        'field': 'standard_work_hours',
                        'before': original_hours,
                        'after': hours
                    }
                )
            
            return Response({'standard_work_hours': float(instance.standard_work_hours)})
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    # 4. Grace Period Minutes
    
    @action(detail=False, methods=['post'], url_path='create-grace-period')
    def create_grace_period(self, request):
        """Create or update grace period minutes for a company."""
        try:
            company_id = request.data.get('company')
            minutes = request.data.get('grace_period_minutes')
            
            if not company_id:
                return Response({"detail": "Company ID is required."}, status=status.HTTP_400_BAD_REQUEST)
                
            if minutes is None:
                return Response({"detail": "Grace period minutes value is required."}, status=status.HTTP_400_BAD_REQUEST)
            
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
            
            # Find or create settings in a transaction
            with transaction.atomic():
                settings, created = AttendanceSettings.objects.get_or_create(
                    company_id=company_id,
                    defaults={
                        'tracking_methods': ['biometric', 'mobile'],
                        'working_days': ['monday', 'tuesday', 'wednesday', 'thursday', 'friday'],
                        'standard_work_hours': 8.0,
                        'grace_period_minutes': minutes,
                        'overtime_enabled': False,
                        'geolocation_required': False
                    }
                )
                
                if created:
                    # Log creation
                    self.create_log(
                        request=request,
                        action='CREATE',
                        model_name='AttendanceSettings',
                        record_id=settings.id,
                        changes={
                            'field': 'grace_period_minutes',
                            'created': True,
                            'grace_period_minutes': minutes
                        }
                    )
                else:
                    # Log the original value before update
                    original_minutes = settings.grace_period_minutes
                    
                    # Update existing settings
                    settings.grace_period_minutes = minutes
                    settings.save()
                    
                    # Log update
                    self.create_log(
                        request=request,
                        action='UPDATE',
                        model_name='AttendanceSettings',
                        record_id=settings.id,
                        changes={
                            'field': 'grace_period_minutes',
                            'before': original_minutes,
                            'after': minutes
                        }
                    )
            
            return Response({
                'id': settings.id,
                'company': settings.company_id,
                'grace_period_minutes': settings.grace_period_minutes,
                'created': created
            })
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['get'], url_path='get-grace-period')
    def get_grace_period(self, request, pk=None):
        """Get grace period minutes for specific settings."""
        try:
            instance = self.get_object()
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceSettings',
                record_id=instance.id,
                changes={
                    'field': 'grace_period_minutes',
                    'grace_period_minutes': instance.grace_period_minutes
                }
            )
            
            return Response({'grace_period_minutes': instance.grace_period_minutes})
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['patch'], url_path='update-grace-period')
    def update_grace_period(self, request, pk=None):
        """Update grace period minutes for specific settings."""
        try:
            instance = self.get_object()
            minutes = request.data.get('grace_period_minutes')
            
            if minutes is None:
                return Response({"detail": "Grace period minutes value is required."}, status=status.HTTP_400_BAD_REQUEST)
            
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
            original_minutes = instance.grace_period_minutes
            
            # Update and save in a transaction
            with transaction.atomic():
                instance.grace_period_minutes = minutes
                instance.save()
                
                # Log the update action
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='AttendanceSettings',
                    record_id=instance.id,
                    changes={
                        'field': 'grace_period_minutes',
                        'before': original_minutes,
                        'after': minutes
                    }
                )
            
            return Response({'grace_period_minutes': instance.grace_period_minutes})
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    